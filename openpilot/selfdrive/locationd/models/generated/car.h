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
void car_err_fun(double *nom_x, double *delta_x, double *out_1049965967726866449);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_8861735235738654787);
void car_H_mod_fun(double *state, double *out_5747814205291435603);
void car_f_fun(double *state, double dt, double *out_4211756603690686007);
void car_F_fun(double *state, double dt, double *out_103206343710783620);
void car_h_25(double *state, double *unused, double *out_4393462788177756090);
void car_H_25(double *state, double *unused, double *out_7795238043233451173);
void car_h_24(double *state, double *unused, double *out_8574308173617330342);
void car_H_24(double *state, double *unused, double *out_8191883347587310668);
void car_h_30(double *state, double *unused, double *out_4118268725893250201);
void car_H_30(double *state, double *unused, double *out_5276905084726202546);
void car_h_26(double *state, double *unused, double *out_9119941993554095846);
void car_H_26(double *state, double *unused, double *out_4490712073472650572);
void car_h_27(double *state, double *unused, double *out_2398780185453975689);
void car_H_27(double *state, double *unused, double *out_7451668396526627457);
void car_h_29(double *state, double *unused, double *out_5061778578794912636);
void car_H_29(double *state, double *unused, double *out_4766673740411810362);
void car_h_28(double *state, double *unused, double *out_205625135354721962);
void car_H_28(double *state, double *unused, double *out_8597671316228210680);
void car_h_31(double *state, double *unused, double *out_6240342610460892306);
void car_H_31(double *state, double *unused, double *out_5116920175706002048);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}