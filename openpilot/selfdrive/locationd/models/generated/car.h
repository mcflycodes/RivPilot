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
void car_err_fun(double *nom_x, double *delta_x, double *out_4759457139366425972);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_23605637820434407);
void car_H_mod_fun(double *state, double *out_791896785525872580);
void car_f_fun(double *state, double dt, double *out_5432665560025700691);
void car_F_fun(double *state, double dt, double *out_8900908225528636059);
void car_h_25(double *state, double *unused, double *out_9053035460746346226);
void car_H_25(double *state, double *unused, double *out_2731151853119492568);
void car_h_24(double *state, double *unused, double *out_7586814325641260618);
void car_H_24(double *state, double *unused, double *out_7477661180086001602);
void car_h_30(double *state, double *unused, double *out_6445982622607720429);
void car_H_30(double *state, double *unused, double *out_4185538488372124187);
void car_h_26(double *state, double *unused, double *out_6999088183440985542);
void car_H_26(double *state, double *unused, double *out_573374116641308033);
void car_h_27(double *state, double *unused, double *out_5241248580317879358);
void car_H_27(double *state, double *unused, double *out_2010775176571699276);
void car_h_29(double *state, double *unused, double *out_5842666737931242912);
void car_H_29(double *state, double *unused, double *out_297412449702148243);
void car_h_28(double *state, double *unused, double *out_5072739556400351106);
void car_H_28(double *state, double *unused, double *out_4784986567367382331);
void car_h_31(double *state, double *unused, double *out_2622873386612854454);
void car_H_31(double *state, double *unused, double *out_4345523397392324685);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}