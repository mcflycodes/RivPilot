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
void car_err_fun(double *nom_x, double *delta_x, double *out_1872250976437723005);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_987146075197492590);
void car_H_mod_fun(double *state, double *out_2173169337802986482);
void car_f_fun(double *state, double dt, double *out_494979023220730016);
void car_F_fun(double *state, double dt, double *out_6408830509495366692);
void car_h_25(double *state, double *unused, double *out_6345546763692434075);
void car_H_25(double *state, double *unused, double *out_7020018888109250755);
void car_h_24(double *state, double *unused, double *out_452765185795731462);
void car_H_24(double *state, double *unused, double *out_9192668487114750321);
void car_h_30(double *state, double *unused, double *out_18047214609381786);
void car_H_30(double *state, double *unused, double *out_103328546617634000);
void car_h_26(double *state, double *unused, double *out_6273871936568429040);
void car_H_26(double *state, double *unused, double *out_7685221866726244637);
void car_h_27(double *state, double *unused, double *out_1343873496031588430);
void car_H_27(double *state, double *unused, double *out_9122622926656635880);
void car_h_29(double *state, double *unused, double *out_2293576032222433920);
void car_H_29(double *state, double *unused, double *out_7409260199787084847);
void car_h_28(double *state, double *unused, double *out_3054078585250040582);
void car_H_28(double *state, double *unused, double *out_9073853602357140518);
void car_h_31(double *state, double *unused, double *out_8239513833588615889);
void car_H_31(double *state, double *unused, double *out_6989372926232290327);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}