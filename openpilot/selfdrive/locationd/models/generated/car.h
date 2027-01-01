#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_err_fun(double *nom_x, double *delta_x, double *out_6944580216476843381);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_4903068412128437191);
void car_H_mod_fun(double *state, double *out_7151382107243032027);
void car_f_fun(double *state, double dt, double *out_59668077171457034);
void car_F_fun(double *state, double dt, double *out_110281586208219030);
void car_h_25(double *state, double *unused, double *out_5089405547691621875);
void car_H_25(double *state, double *unused, double *out_8100503029271514236);
void car_h_24(double *state, double *unused, double *out_6616512511277458193);
void car_H_24(double *state, double *unused, double *out_8169026620830887407);
void car_h_30(double *state, double *unused, double *out_7136961343170915772);
void car_H_30(double *state, double *unused, double *out_3572806699143906038);
void car_h_26(double *state, double *unused, double *out_7740277227847393289);
void car_H_26(double *state, double *unused, double *out_4358999710397458012);
void car_h_27(double *state, double *unused, double *out_2485000226882924224);
void car_H_27(double *state, double *unused, double *out_1398043387343481127);
void car_h_29(double *state, double *unused, double *out_8080471196072578207);
void car_H_29(double *state, double *unused, double *out_4083038043458298222);
void car_h_28(double *state, double *unused, double *out_7486673494543769869);
void car_H_28(double *state, double *unused, double *out_6046668315023624473);
void car_h_31(double *state, double *unused, double *out_1066041648149038254);
void car_H_31(double *state, double *unused, double *out_3732791608164106536);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}